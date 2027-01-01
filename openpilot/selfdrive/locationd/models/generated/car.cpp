#include "car.h"

namespace {
#define DIM 9
#define EDIM 9
#define MEDIM 9
typedef void (*Hfun)(double *, double *, double *);

double rotational_inertia;

void set_rotational_inertia(double x){ rotational_inertia = x;}

double center_to_front;

void set_center_to_front(double x){ center_to_front = x;}

double center_to_rear;

void set_center_to_rear(double x){ center_to_rear = x;}

double stiffness_front;

void set_stiffness_front(double x){ stiffness_front = x;}

double stiffness_rear;

void set_stiffness_rear(double x){ stiffness_rear = x;}
const static double MAHA_THRESH_25 = 3.8414588206941227;
const static double MAHA_THRESH_24 = 5.991464547107981;
const static double MAHA_THRESH_30 = 3.8414588206941227;
const static double MAHA_THRESH_26 = 3.8414588206941227;
const static double MAHA_THRESH_27 = 3.8414588206941227;
const static double MAHA_THRESH_29 = 3.8414588206941227;
const static double MAHA_THRESH_28 = 3.8414588206941227;
const static double MAHA_THRESH_31 = 3.8414588206941227;

/******************************************************************************
 *                      Code generated with SymPy 1.14.0                      *
 *                                                                            *
 *              See http://www.sympy.org/ for more information.               *
 *                                                                            *
 *                         This file is part of 'ekf'                         *
 ******************************************************************************/
void err_fun(double *nom_x, double *delta_x, double *out_6944580216476843381) {
   out_6944580216476843381[0] = delta_x[0] + nom_x[0];
   out_6944580216476843381[1] = delta_x[1] + nom_x[1];
   out_6944580216476843381[2] = delta_x[2] + nom_x[2];
   out_6944580216476843381[3] = delta_x[3] + nom_x[3];
   out_6944580216476843381[4] = delta_x[4] + nom_x[4];
   out_6944580216476843381[5] = delta_x[5] + nom_x[5];
   out_6944580216476843381[6] = delta_x[6] + nom_x[6];
   out_6944580216476843381[7] = delta_x[7] + nom_x[7];
   out_6944580216476843381[8] = delta_x[8] + nom_x[8];
}
void inv_err_fun(double *nom_x, double *true_x, double *out_4903068412128437191) {
   out_4903068412128437191[0] = -nom_x[0] + true_x[0];
   out_4903068412128437191[1] = -nom_x[1] + true_x[1];
   out_4903068412128437191[2] = -nom_x[2] + true_x[2];
   out_4903068412128437191[3] = -nom_x[3] + true_x[3];
   out_4903068412128437191[4] = -nom_x[4] + true_x[4];
   out_4903068412128437191[5] = -nom_x[5] + true_x[5];
   out_4903068412128437191[6] = -nom_x[6] + true_x[6];
   out_4903068412128437191[7] = -nom_x[7] + true_x[7];
   out_4903068412128437191[8] = -nom_x[8] + true_x[8];
}
void H_mod_fun(double *state, double *out_7151382107243032027) {
   out_7151382107243032027[0] = 1.0;
   out_7151382107243032027[1] = 0.0;
   out_7151382107243032027[2] = 0.0;
   out_7151382107243032027[3] = 0.0;
   out_7151382107243032027[4] = 0.0;
   out_7151382107243032027[5] = 0.0;
   out_7151382107243032027[6] = 0.0;
   out_7151382107243032027[7] = 0.0;
   out_7151382107243032027[8] = 0.0;
   out_7151382107243032027[9] = 0.0;
   out_7151382107243032027[10] = 1.0;
   out_7151382107243032027[11] = 0.0;
   out_7151382107243032027[12] = 0.0;
   out_7151382107243032027[13] = 0.0;
   out_7151382107243032027[14] = 0.0;
   out_7151382107243032027[15] = 0.0;
   out_7151382107243032027[16] = 0.0;
   out_7151382107243032027[17] = 0.0;
   out_7151382107243032027[18] = 0.0;
   out_7151382107243032027[19] = 0.0;
   out_7151382107243032027[20] = 1.0;
   out_7151382107243032027[21] = 0.0;
   out_7151382107243032027[22] = 0.0;
   out_7151382107243032027[23] = 0.0;
   out_7151382107243032027[24] = 0.0;
   out_7151382107243032027[25] = 0.0;
   out_7151382107243032027[26] = 0.0;
   out_7151382107243032027[27] = 0.0;
   out_7151382107243032027[28] = 0.0;
   out_7151382107243032027[29] = 0.0;
   out_7151382107243032027[30] = 1.0;
   out_7151382107243032027[31] = 0.0;
   out_7151382107243032027[32] = 0.0;
   out_7151382107243032027[33] = 0.0;
   out_7151382107243032027[34] = 0.0;
   out_7151382107243032027[35] = 0.0;
   out_7151382107243032027[36] = 0.0;
   out_7151382107243032027[37] = 0.0;
   out_7151382107243032027[38] = 0.0;
   out_7151382107243032027[39] = 0.0;
   out_7151382107243032027[40] = 1.0;
   out_7151382107243032027[41] = 0.0;
   out_7151382107243032027[42] = 0.0;
   out_7151382107243032027[43] = 0.0;
   out_7151382107243032027[44] = 0.0;
   out_7151382107243032027[45] = 0.0;
   out_7151382107243032027[46] = 0.0;
   out_7151382107243032027[47] = 0.0;
   out_7151382107243032027[48] = 0.0;
   out_7151382107243032027[49] = 0.0;
   out_7151382107243032027[50] = 1.0;
   out_7151382107243032027[51] = 0.0;
   out_7151382107243032027[52] = 0.0;
   out_7151382107243032027[53] = 0.0;
   out_7151382107243032027[54] = 0.0;
   out_7151382107243032027[55] = 0.0;
   out_7151382107243032027[56] = 0.0;
   out_7151382107243032027[57] = 0.0;
   out_7151382107243032027[58] = 0.0;
   out_7151382107243032027[59] = 0.0;
   out_7151382107243032027[60] = 1.0;
   out_7151382107243032027[61] = 0.0;
   out_7151382107243032027[62] = 0.0;
   out_7151382107243032027[63] = 0.0;
   out_7151382107243032027[64] = 0.0;
   out_7151382107243032027[65] = 0.0;
   out_7151382107243032027[66] = 0.0;
   out_7151382107243032027[67] = 0.0;
   out_7151382107243032027[68] = 0.0;
   out_7151382107243032027[69] = 0.0;
   out_7151382107243032027[70] = 1.0;
   out_7151382107243032027[71] = 0.0;
   out_7151382107243032027[72] = 0.0;
   out_7151382107243032027[73] = 0.0;
   out_7151382107243032027[74] = 0.0;
   out_7151382107243032027[75] = 0.0;
   out_7151382107243032027[76] = 0.0;
   out_7151382107243032027[77] = 0.0;
   out_7151382107243032027[78] = 0.0;
   out_7151382107243032027[79] = 0.0;
   out_7151382107243032027[80] = 1.0;
}
void f_fun(double *state, double dt, double *out_59668077171457034) {
   out_59668077171457034[0] = state[0];
   out_59668077171457034[1] = state[1];
   out_59668077171457034[2] = state[2];
   out_59668077171457034[3] = state[3];
   out_59668077171457034[4] = state[4];
   out_59668077171457034[5] = dt*(stiffness_front*(-state[2] - state[3] + state[7])*state[0]/state[1] + (-stiffness_front*state[0] - stiffness_rear*state[0])*state[5]/state[4] + ((-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/state[4] - state[4])*state[6] - 9.8100000000000005*state[8]) + state[5];
   out_59668077171457034[6] = dt*(center_to_front*stiffness_front*(-state[2] - state[3] + state[7])*state[0]/(rotational_inertia*state[1]) + (-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])*state[5]/(rotational_inertia*state[4]) + (-pow(center_to_front, 2)*stiffness_front*state[0] - pow(center_to_rear, 2)*stiffness_rear*state[0])*state[6]/(rotational_inertia*state[4])) + state[6];
   out_59668077171457034[7] = state[7];
   out_59668077171457034[8] = state[8];
}
void F_fun(double *state, double dt, double *out_110281586208219030) {
   out_110281586208219030[0] = 1;
   out_110281586208219030[1] = 0;
   out_110281586208219030[2] = 0;
   out_110281586208219030[3] = 0;
   out_110281586208219030[4] = 0;
   out_110281586208219030[5] = 0;
   out_110281586208219030[6] = 0;
   out_110281586208219030[7] = 0;
   out_110281586208219030[8] = 0;
   out_110281586208219030[9] = 0;
   out_110281586208219030[10] = 1;
   out_110281586208219030[11] = 0;
   out_110281586208219030[12] = 0;
   out_110281586208219030[13] = 0;
   out_110281586208219030[14] = 0;
   out_110281586208219030[15] = 0;
   out_110281586208219030[16] = 0;
   out_110281586208219030[17] = 0;
   out_110281586208219030[18] = 0;
   out_110281586208219030[19] = 0;
   out_110281586208219030[20] = 1;
   out_110281586208219030[21] = 0;
   out_110281586208219030[22] = 0;
   out_110281586208219030[23] = 0;
   out_110281586208219030[24] = 0;
   out_110281586208219030[25] = 0;
   out_110281586208219030[26] = 0;
   out_110281586208219030[27] = 0;
   out_110281586208219030[28] = 0;
   out_110281586208219030[29] = 0;
   out_110281586208219030[30] = 1;
   out_110281586208219030[31] = 0;
   out_110281586208219030[32] = 0;
   out_110281586208219030[33] = 0;
   out_110281586208219030[34] = 0;
   out_110281586208219030[35] = 0;
   out_110281586208219030[36] = 0;
   out_110281586208219030[37] = 0;
   out_110281586208219030[38] = 0;
   out_110281586208219030[39] = 0;
   out_110281586208219030[40] = 1;
   out_110281586208219030[41] = 0;
   out_110281586208219030[42] = 0;
   out_110281586208219030[43] = 0;
   out_110281586208219030[44] = 0;
   out_110281586208219030[45] = dt*(stiffness_front*(-state[2] - state[3] + state[7])/state[1] + (-stiffness_front - stiffness_rear)*state[5]/state[4] + (-center_to_front*stiffness_front + center_to_rear*stiffness_rear)*state[6]/state[4]);
   out_110281586208219030[46] = -dt*stiffness_front*(-state[2] - state[3] + state[7])*state[0]/pow(state[1], 2);
   out_110281586208219030[47] = -dt*stiffness_front*state[0]/state[1];
   out_110281586208219030[48] = -dt*stiffness_front*state[0]/state[1];
   out_110281586208219030[49] = dt*(-(-stiffness_front*state[0] - stiffness_rear*state[0])*state[5]/pow(state[4], 2) + (-(-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/pow(state[4], 2) - 1)*state[6]);
   out_110281586208219030[50] = dt*(-stiffness_front*state[0] - stiffness_rear*state[0])/state[4] + 1;
   out_110281586208219030[51] = dt*((-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/state[4] - state[4]);
   out_110281586208219030[52] = dt*stiffness_front*state[0]/state[1];
   out_110281586208219030[53] = -9.8100000000000005*dt;
   out_110281586208219030[54] = dt*(center_to_front*stiffness_front*(-state[2] - state[3] + state[7])/(rotational_inertia*state[1]) + (-center_to_front*stiffness_front + center_to_rear*stiffness_rear)*state[5]/(rotational_inertia*state[4]) + (-pow(center_to_front, 2)*stiffness_front - pow(center_to_rear, 2)*stiffness_rear)*state[6]/(rotational_inertia*state[4]));
   out_110281586208219030[55] = -center_to_front*dt*stiffness_front*(-state[2] - state[3] + state[7])*state[0]/(rotational_inertia*pow(state[1], 2));
   out_110281586208219030[56] = -center_to_front*dt*stiffness_front*state[0]/(rotational_inertia*state[1]);
   out_110281586208219030[57] = -center_to_front*dt*stiffness_front*state[0]/(rotational_inertia*state[1]);
   out_110281586208219030[58] = dt*(-(-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])*state[5]/(rotational_inertia*pow(state[4], 2)) - (-pow(center_to_front, 2)*stiffness_front*state[0] - pow(center_to_rear, 2)*stiffness_rear*state[0])*state[6]/(rotational_inertia*pow(state[4], 2)));
   out_110281586208219030[59] = dt*(-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/(rotational_inertia*state[4]);
   out_110281586208219030[60] = dt*(-pow(center_to_front, 2)*stiffness_front*state[0] - pow(center_to_rear, 2)*stiffness_rear*state[0])/(rotational_inertia*state[4]) + 1;
   out_110281586208219030[61] = center_to_front*dt*stiffness_front*state[0]/(rotational_inertia*state[1]);
   out_110281586208219030[62] = 0;
   out_110281586208219030[63] = 0;
   out_110281586208219030[64] = 0;
   out_110281586208219030[65] = 0;
   out_110281586208219030[66] = 0;
   out_110281586208219030[67] = 0;
   out_110281586208219030[68] = 0;
   out_110281586208219030[69] = 0;
   out_110281586208219030[70] = 1;
   out_110281586208219030[71] = 0;
   out_110281586208219030[72] = 0;
   out_110281586208219030[73] = 0;
   out_110281586208219030[74] = 0;
   out_110281586208219030[75] = 0;
   out_110281586208219030[76] = 0;
   out_110281586208219030[77] = 0;
   out_110281586208219030[78] = 0;
   out_110281586208219030[79] = 0;
   out_110281586208219030[80] = 1;
}
void h_25(double *state, double *unused, double *out_5089405547691621875) {
   out_5089405547691621875[0] = state[6];
}
void H_25(double *state, double *unused, double *out_8100503029271514236) {
   out_8100503029271514236[0] = 0;
   out_8100503029271514236[1] = 0;
   out_8100503029271514236[2] = 0;
   out_8100503029271514236[3] = 0;
   out_8100503029271514236[4] = 0;
   out_8100503029271514236[5] = 0;
   out_8100503029271514236[6] = 1;
   out_8100503029271514236[7] = 0;
   out_8100503029271514236[8] = 0;
}
void h_24(double *state, double *unused, double *out_6616512511277458193) {
   out_6616512511277458193[0] = state[4];
   out_6616512511277458193[1] = state[5];
}
void H_24(double *state, double *unused, double *out_8169026620830887407) {
   out_8169026620830887407[0] = 0;
   out_8169026620830887407[1] = 0;
   out_8169026620830887407[2] = 0;
   out_8169026620830887407[3] = 0;
   out_8169026620830887407[4] = 1;
   out_8169026620830887407[5] = 0;
   out_8169026620830887407[6] = 0;
   out_8169026620830887407[7] = 0;
   out_8169026620830887407[8] = 0;
   out_8169026620830887407[9] = 0;
   out_8169026620830887407[10] = 0;
   out_8169026620830887407[11] = 0;
   out_8169026620830887407[12] = 0;
   out_8169026620830887407[13] = 0;
   out_8169026620830887407[14] = 1;
   out_8169026620830887407[15] = 0;
   out_8169026620830887407[16] = 0;
   out_8169026620830887407[17] = 0;
}
void h_30(double *state, double *unused, double *out_7136961343170915772) {
   out_7136961343170915772[0] = state[4];
}
void H_30(double *state, double *unused, double *out_3572806699143906038) {
   out_3572806699143906038[0] = 0;
   out_3572806699143906038[1] = 0;
   out_3572806699143906038[2] = 0;
   out_3572806699143906038[3] = 0;
   out_3572806699143906038[4] = 1;
   out_3572806699143906038[5] = 0;
   out_3572806699143906038[6] = 0;
   out_3572806699143906038[7] = 0;
   out_3572806699143906038[8] = 0;
}
void h_26(double *state, double *unused, double *out_7740277227847393289) {
   out_7740277227847393289[0] = state[7];
}
void H_26(double *state, double *unused, double *out_4358999710397458012) {
   out_4358999710397458012[0] = 0;
   out_4358999710397458012[1] = 0;
   out_4358999710397458012[2] = 0;
   out_4358999710397458012[3] = 0;
   out_4358999710397458012[4] = 0;
   out_4358999710397458012[5] = 0;
   out_4358999710397458012[6] = 0;
   out_4358999710397458012[7] = 1;
   out_4358999710397458012[8] = 0;
}
void h_27(double *state, double *unused, double *out_2485000226882924224) {
   out_2485000226882924224[0] = state[3];
}
void H_27(double *state, double *unused, double *out_1398043387343481127) {
   out_1398043387343481127[0] = 0;
   out_1398043387343481127[1] = 0;
   out_1398043387343481127[2] = 0;
   out_1398043387343481127[3] = 1;
   out_1398043387343481127[4] = 0;
   out_1398043387343481127[5] = 0;
   out_1398043387343481127[6] = 0;
   out_1398043387343481127[7] = 0;
   out_1398043387343481127[8] = 0;
}
void h_29(double *state, double *unused, double *out_8080471196072578207) {
   out_8080471196072578207[0] = state[1];
}
void H_29(double *state, double *unused, double *out_4083038043458298222) {
   out_4083038043458298222[0] = 0;
   out_4083038043458298222[1] = 1;
   out_4083038043458298222[2] = 0;
   out_4083038043458298222[3] = 0;
   out_4083038043458298222[4] = 0;
   out_4083038043458298222[5] = 0;
   out_4083038043458298222[6] = 0;
   out_4083038043458298222[7] = 0;
   out_4083038043458298222[8] = 0;
}
void h_28(double *state, double *unused, double *out_7486673494543769869) {
   out_7486673494543769869[0] = state[0];
}
void H_28(double *state, double *unused, double *out_6046668315023624473) {
   out_6046668315023624473[0] = 1;
   out_6046668315023624473[1] = 0;
   out_6046668315023624473[2] = 0;
   out_6046668315023624473[3] = 0;
   out_6046668315023624473[4] = 0;
   out_6046668315023624473[5] = 0;
   out_6046668315023624473[6] = 0;
   out_6046668315023624473[7] = 0;
   out_6046668315023624473[8] = 0;
}
void h_31(double *state, double *unused, double *out_1066041648149038254) {
   out_1066041648149038254[0] = state[8];
}
void H_31(double *state, double *unused, double *out_3732791608164106536) {
   out_3732791608164106536[0] = 0;
   out_3732791608164106536[1] = 0;
   out_3732791608164106536[2] = 0;
   out_3732791608164106536[3] = 0;
   out_3732791608164106536[4] = 0;
   out_3732791608164106536[5] = 0;
   out_3732791608164106536[6] = 0;
   out_3732791608164106536[7] = 0;
   out_3732791608164106536[8] = 1;
}
#include <eigen3/Eigen/Dense>
#include <iostream>

typedef Eigen::Matrix<double, DIM, DIM, Eigen::RowMajor> DDM;
typedef Eigen::Matrix<double, EDIM, EDIM, Eigen::RowMajor> EEM;
typedef Eigen::Matrix<double, DIM, EDIM, Eigen::RowMajor> DEM;

void predict(double *in_x, double *in_P, double *in_Q, double dt) {
  typedef Eigen::Matrix<double, MEDIM, MEDIM, Eigen::RowMajor> RRM;

  double nx[DIM] = {0};
  double in_F[EDIM*EDIM] = {0};

  // functions from sympy
  f_fun(in_x, dt, nx);
  F_fun(in_x, dt, in_F);


  EEM F(in_F);
  EEM P(in_P);
  EEM Q(in_Q);

  RRM F_main = F.topLeftCorner(MEDIM, MEDIM);
  P.topLeftCorner(MEDIM, MEDIM) = (F_main * P.topLeftCorner(MEDIM, MEDIM)) * F_main.transpose();
  P.topRightCorner(MEDIM, EDIM - MEDIM) = F_main * P.topRightCorner(MEDIM, EDIM - MEDIM);
  P.bottomLeftCorner(EDIM - MEDIM, MEDIM) = P.bottomLeftCorner(EDIM - MEDIM, MEDIM) * F_main.transpose();

  P = P + dt*Q;

  // copy out state
  memcpy(in_x, nx, DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
}

// note: extra_args dim only correct when null space projecting
// otherwise 1
template <int ZDIM, int EADIM, bool MAHA_TEST>
void update(double *in_x, double *in_P, Hfun h_fun, Hfun H_fun, Hfun Hea_fun, double *in_z, double *in_R, double *in_ea, double MAHA_THRESHOLD) {
  typedef Eigen::Matrix<double, ZDIM, ZDIM, Eigen::RowMajor> ZZM;
  typedef Eigen::Matrix<double, ZDIM, DIM, Eigen::RowMajor> ZDM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, EDIM, Eigen::RowMajor> XEM;
  //typedef Eigen::Matrix<double, EDIM, ZDIM, Eigen::RowMajor> EZM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, 1> X1M;
  typedef Eigen::Matrix<double, Eigen::Dynamic, Eigen::Dynamic, Eigen::RowMajor> XXM;

  double in_hx[ZDIM] = {0};
  double in_H[ZDIM * DIM] = {0};
  double in_H_mod[EDIM * DIM] = {0};
  double delta_x[EDIM] = {0};
  double x_new[DIM] = {0};


  // state x, P
  Eigen::Matrix<double, ZDIM, 1> z(in_z);
  EEM P(in_P);
  ZZM pre_R(in_R);

  // functions from sympy
  h_fun(in_x, in_ea, in_hx);
  H_fun(in_x, in_ea, in_H);
  ZDM pre_H(in_H);

  // get y (y = z - hx)
  Eigen::Matrix<double, ZDIM, 1> pre_y(in_hx); pre_y = z - pre_y;
  X1M y; XXM H; XXM R;
  if (Hea_fun){
    typedef Eigen::Matrix<double, ZDIM, EADIM, Eigen::RowMajor> ZAM;
    double in_Hea[ZDIM * EADIM] = {0};
    Hea_fun(in_x, in_ea, in_Hea);
    ZAM Hea(in_Hea);
    XXM A = Hea.transpose().fullPivLu().kernel();


    y = A.transpose() * pre_y;
    H = A.transpose() * pre_H;
    R = A.transpose() * pre_R * A;
  } else {
    y = pre_y;
    H = pre_H;
    R = pre_R;
  }
  // get modified H
  H_mod_fun(in_x, in_H_mod);
  DEM H_mod(in_H_mod);
  XEM H_err = H * H_mod;

  // Do mahalobis distance test
  if (MAHA_TEST){
    XXM a = (H_err * P * H_err.transpose() + R).inverse();
    double maha_dist = y.transpose() * a * y;
    if (maha_dist > MAHA_THRESHOLD){
      R = 1.0e16 * R;
    }
  }

  // Outlier resilient weighting
  double weight = 1;//(1.5)/(1 + y.squaredNorm()/R.sum());

  // kalman gains and I_KH
  XXM S = ((H_err * P) * H_err.transpose()) + R/weight;
  XEM KT = S.fullPivLu().solve(H_err * P.transpose());
  //EZM K = KT.transpose(); TODO: WHY DOES THIS NOT COMPILE?
  //EZM K = S.fullPivLu().solve(H_err * P.transpose()).transpose();
  //std::cout << "Here is the matrix rot:\n" << K << std::endl;
  EEM I_KH = Eigen::Matrix<double, EDIM, EDIM>::Identity() - (KT.transpose() * H_err);

  // update state by injecting dx
  Eigen::Matrix<double, EDIM, 1> dx(delta_x);
  dx  = (KT.transpose() * y);
  memcpy(delta_x, dx.data(), EDIM * sizeof(double));
  err_fun(in_x, delta_x, x_new);
  Eigen::Matrix<double, DIM, 1> x(x_new);

  // update cov
  P = ((I_KH * P) * I_KH.transpose()) + ((KT.transpose() * R) * KT);

  // copy out state
  memcpy(in_x, x.data(), DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
  memcpy(in_z, y.data(), y.rows() * sizeof(double));
}




}
extern "C" {

void car_update_25(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_25, H_25, NULL, in_z, in_R, in_ea, MAHA_THRESH_25);
}
void car_update_24(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<2, 3, 0>(in_x, in_P, h_24, H_24, NULL, in_z, in_R, in_ea, MAHA_THRESH_24);
}
void car_update_30(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_30, H_30, NULL, in_z, in_R, in_ea, MAHA_THRESH_30);
}
void car_update_26(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_26, H_26, NULL, in_z, in_R, in_ea, MAHA_THRESH_26);
}
void car_update_27(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_27, H_27, NULL, in_z, in_R, in_ea, MAHA_THRESH_27);
}
void car_update_29(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_29, H_29, NULL, in_z, in_R, in_ea, MAHA_THRESH_29);
}
void car_update_28(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_28, H_28, NULL, in_z, in_R, in_ea, MAHA_THRESH_28);
}
void car_update_31(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_31, H_31, NULL, in_z, in_R, in_ea, MAHA_THRESH_31);
}
void car_err_fun(double *nom_x, double *delta_x, double *out_6944580216476843381) {
  err_fun(nom_x, delta_x, out_6944580216476843381);
}
void car_inv_err_fun(double *nom_x, double *true_x, double *out_4903068412128437191) {
  inv_err_fun(nom_x, true_x, out_4903068412128437191);
}
void car_H_mod_fun(double *state, double *out_7151382107243032027) {
  H_mod_fun(state, out_7151382107243032027);
}
void car_f_fun(double *state, double dt, double *out_59668077171457034) {
  f_fun(state,  dt, out_59668077171457034);
}
void car_F_fun(double *state, double dt, double *out_110281586208219030) {
  F_fun(state,  dt, out_110281586208219030);
}
void car_h_25(double *state, double *unused, double *out_5089405547691621875) {
  h_25(state, unused, out_5089405547691621875);
}
void car_H_25(double *state, double *unused, double *out_8100503029271514236) {
  H_25(state, unused, out_8100503029271514236);
}
void car_h_24(double *state, double *unused, double *out_6616512511277458193) {
  h_24(state, unused, out_6616512511277458193);
}
void car_H_24(double *state, double *unused, double *out_8169026620830887407) {
  H_24(state, unused, out_8169026620830887407);
}
void car_h_30(double *state, double *unused, double *out_7136961343170915772) {
  h_30(state, unused, out_7136961343170915772);
}
void car_H_30(double *state, double *unused, double *out_3572806699143906038) {
  H_30(state, unused, out_3572806699143906038);
}
void car_h_26(double *state, double *unused, double *out_7740277227847393289) {
  h_26(state, unused, out_7740277227847393289);
}
void car_H_26(double *state, double *unused, double *out_4358999710397458012) {
  H_26(state, unused, out_4358999710397458012);
}
void car_h_27(double *state, double *unused, double *out_2485000226882924224) {
  h_27(state, unused, out_2485000226882924224);
}
void car_H_27(double *state, double *unused, double *out_1398043387343481127) {
  H_27(state, unused, out_1398043387343481127);
}
void car_h_29(double *state, double *unused, double *out_8080471196072578207) {
  h_29(state, unused, out_8080471196072578207);
}
void car_H_29(double *state, double *unused, double *out_4083038043458298222) {
  H_29(state, unused, out_4083038043458298222);
}
void car_h_28(double *state, double *unused, double *out_7486673494543769869) {
  h_28(state, unused, out_7486673494543769869);
}
void car_H_28(double *state, double *unused, double *out_6046668315023624473) {
  H_28(state, unused, out_6046668315023624473);
}
void car_h_31(double *state, double *unused, double *out_1066041648149038254) {
  h_31(state, unused, out_1066041648149038254);
}
void car_H_31(double *state, double *unused, double *out_3732791608164106536) {
  H_31(state, unused, out_3732791608164106536);
}
void car_predict(double *in_x, double *in_P, double *in_Q, double dt) {
  predict(in_x, in_P, in_Q, dt);
}
void car_set_rotational_inertia(double x) {
  set_rotational_inertia(x);
}
void car_set_center_to_front(double x) {
  set_center_to_front(x);
}
void car_set_center_to_rear(double x) {
  set_center_to_rear(x);
}
void car_set_stiffness_front(double x) {
  set_stiffness_front(x);
}
void car_set_stiffness_rear(double x) {
  set_stiffness_rear(x);
}
}

const EKF car = {
  .name = "car",
  .kinds = { 25, 24, 30, 26, 27, 29, 28, 31 },
  .feature_kinds = {  },
  .f_fun = car_f_fun,
  .F_fun = car_F_fun,
  .err_fun = car_err_fun,
  .inv_err_fun = car_inv_err_fun,
  .H_mod_fun = car_H_mod_fun,
  .predict = car_predict,
  .hs = {
    { 25, car_h_25 },
    { 24, car_h_24 },
    { 30, car_h_30 },
    { 26, car_h_26 },
    { 27, car_h_27 },
    { 29, car_h_29 },
    { 28, car_h_28 },
    { 31, car_h_31 },
  },
  .Hs = {
    { 25, car_H_25 },
    { 24, car_H_24 },
    { 30, car_H_30 },
    { 26, car_H_26 },
    { 27, car_H_27 },
    { 29, car_H_29 },
    { 28, car_H_28 },
    { 31, car_H_31 },
  },
  .updates = {
    { 25, car_update_25 },
    { 24, car_update_24 },
    { 30, car_update_30 },
    { 26, car_update_26 },
    { 27, car_update_27 },
    { 29, car_update_29 },
    { 28, car_update_28 },
    { 31, car_update_31 },
  },
  .Hes = {
  },
  .sets = {
    { "rotational_inertia", car_set_rotational_inertia },
    { "center_to_front", car_set_center_to_front },
    { "center_to_rear", car_set_center_to_rear },
    { "stiffness_front", car_set_stiffness_front },
    { "stiffness_rear", car_set_stiffness_rear },
  },
  .extra_routines = {
  },
};

ekf_lib_init(car)

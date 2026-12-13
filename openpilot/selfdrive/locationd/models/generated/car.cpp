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
void err_fun(double *nom_x, double *delta_x, double *out_4759457139366425972) {
   out_4759457139366425972[0] = delta_x[0] + nom_x[0];
   out_4759457139366425972[1] = delta_x[1] + nom_x[1];
   out_4759457139366425972[2] = delta_x[2] + nom_x[2];
   out_4759457139366425972[3] = delta_x[3] + nom_x[3];
   out_4759457139366425972[4] = delta_x[4] + nom_x[4];
   out_4759457139366425972[5] = delta_x[5] + nom_x[5];
   out_4759457139366425972[6] = delta_x[6] + nom_x[6];
   out_4759457139366425972[7] = delta_x[7] + nom_x[7];
   out_4759457139366425972[8] = delta_x[8] + nom_x[8];
}
void inv_err_fun(double *nom_x, double *true_x, double *out_23605637820434407) {
   out_23605637820434407[0] = -nom_x[0] + true_x[0];
   out_23605637820434407[1] = -nom_x[1] + true_x[1];
   out_23605637820434407[2] = -nom_x[2] + true_x[2];
   out_23605637820434407[3] = -nom_x[3] + true_x[3];
   out_23605637820434407[4] = -nom_x[4] + true_x[4];
   out_23605637820434407[5] = -nom_x[5] + true_x[5];
   out_23605637820434407[6] = -nom_x[6] + true_x[6];
   out_23605637820434407[7] = -nom_x[7] + true_x[7];
   out_23605637820434407[8] = -nom_x[8] + true_x[8];
}
void H_mod_fun(double *state, double *out_791896785525872580) {
   out_791896785525872580[0] = 1.0;
   out_791896785525872580[1] = 0.0;
   out_791896785525872580[2] = 0.0;
   out_791896785525872580[3] = 0.0;
   out_791896785525872580[4] = 0.0;
   out_791896785525872580[5] = 0.0;
   out_791896785525872580[6] = 0.0;
   out_791896785525872580[7] = 0.0;
   out_791896785525872580[8] = 0.0;
   out_791896785525872580[9] = 0.0;
   out_791896785525872580[10] = 1.0;
   out_791896785525872580[11] = 0.0;
   out_791896785525872580[12] = 0.0;
   out_791896785525872580[13] = 0.0;
   out_791896785525872580[14] = 0.0;
   out_791896785525872580[15] = 0.0;
   out_791896785525872580[16] = 0.0;
   out_791896785525872580[17] = 0.0;
   out_791896785525872580[18] = 0.0;
   out_791896785525872580[19] = 0.0;
   out_791896785525872580[20] = 1.0;
   out_791896785525872580[21] = 0.0;
   out_791896785525872580[22] = 0.0;
   out_791896785525872580[23] = 0.0;
   out_791896785525872580[24] = 0.0;
   out_791896785525872580[25] = 0.0;
   out_791896785525872580[26] = 0.0;
   out_791896785525872580[27] = 0.0;
   out_791896785525872580[28] = 0.0;
   out_791896785525872580[29] = 0.0;
   out_791896785525872580[30] = 1.0;
   out_791896785525872580[31] = 0.0;
   out_791896785525872580[32] = 0.0;
   out_791896785525872580[33] = 0.0;
   out_791896785525872580[34] = 0.0;
   out_791896785525872580[35] = 0.0;
   out_791896785525872580[36] = 0.0;
   out_791896785525872580[37] = 0.0;
   out_791896785525872580[38] = 0.0;
   out_791896785525872580[39] = 0.0;
   out_791896785525872580[40] = 1.0;
   out_791896785525872580[41] = 0.0;
   out_791896785525872580[42] = 0.0;
   out_791896785525872580[43] = 0.0;
   out_791896785525872580[44] = 0.0;
   out_791896785525872580[45] = 0.0;
   out_791896785525872580[46] = 0.0;
   out_791896785525872580[47] = 0.0;
   out_791896785525872580[48] = 0.0;
   out_791896785525872580[49] = 0.0;
   out_791896785525872580[50] = 1.0;
   out_791896785525872580[51] = 0.0;
   out_791896785525872580[52] = 0.0;
   out_791896785525872580[53] = 0.0;
   out_791896785525872580[54] = 0.0;
   out_791896785525872580[55] = 0.0;
   out_791896785525872580[56] = 0.0;
   out_791896785525872580[57] = 0.0;
   out_791896785525872580[58] = 0.0;
   out_791896785525872580[59] = 0.0;
   out_791896785525872580[60] = 1.0;
   out_791896785525872580[61] = 0.0;
   out_791896785525872580[62] = 0.0;
   out_791896785525872580[63] = 0.0;
   out_791896785525872580[64] = 0.0;
   out_791896785525872580[65] = 0.0;
   out_791896785525872580[66] = 0.0;
   out_791896785525872580[67] = 0.0;
   out_791896785525872580[68] = 0.0;
   out_791896785525872580[69] = 0.0;
   out_791896785525872580[70] = 1.0;
   out_791896785525872580[71] = 0.0;
   out_791896785525872580[72] = 0.0;
   out_791896785525872580[73] = 0.0;
   out_791896785525872580[74] = 0.0;
   out_791896785525872580[75] = 0.0;
   out_791896785525872580[76] = 0.0;
   out_791896785525872580[77] = 0.0;
   out_791896785525872580[78] = 0.0;
   out_791896785525872580[79] = 0.0;
   out_791896785525872580[80] = 1.0;
}
void f_fun(double *state, double dt, double *out_5432665560025700691) {
   out_5432665560025700691[0] = state[0];
   out_5432665560025700691[1] = state[1];
   out_5432665560025700691[2] = state[2];
   out_5432665560025700691[3] = state[3];
   out_5432665560025700691[4] = state[4];
   out_5432665560025700691[5] = dt*(stiffness_front*(-state[2] - state[3] + state[7])*state[0]/state[1] + (-stiffness_front*state[0] - stiffness_rear*state[0])*state[5]/state[4] + ((-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/state[4] - state[4])*state[6] - 9.8100000000000005*state[8]) + state[5];
   out_5432665560025700691[6] = dt*(center_to_front*stiffness_front*(-state[2] - state[3] + state[7])*state[0]/(rotational_inertia*state[1]) + (-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])*state[5]/(rotational_inertia*state[4]) + (-pow(center_to_front, 2)*stiffness_front*state[0] - pow(center_to_rear, 2)*stiffness_rear*state[0])*state[6]/(rotational_inertia*state[4])) + state[6];
   out_5432665560025700691[7] = state[7];
   out_5432665560025700691[8] = state[8];
}
void F_fun(double *state, double dt, double *out_8900908225528636059) {
   out_8900908225528636059[0] = 1;
   out_8900908225528636059[1] = 0;
   out_8900908225528636059[2] = 0;
   out_8900908225528636059[3] = 0;
   out_8900908225528636059[4] = 0;
   out_8900908225528636059[5] = 0;
   out_8900908225528636059[6] = 0;
   out_8900908225528636059[7] = 0;
   out_8900908225528636059[8] = 0;
   out_8900908225528636059[9] = 0;
   out_8900908225528636059[10] = 1;
   out_8900908225528636059[11] = 0;
   out_8900908225528636059[12] = 0;
   out_8900908225528636059[13] = 0;
   out_8900908225528636059[14] = 0;
   out_8900908225528636059[15] = 0;
   out_8900908225528636059[16] = 0;
   out_8900908225528636059[17] = 0;
   out_8900908225528636059[18] = 0;
   out_8900908225528636059[19] = 0;
   out_8900908225528636059[20] = 1;
   out_8900908225528636059[21] = 0;
   out_8900908225528636059[22] = 0;
   out_8900908225528636059[23] = 0;
   out_8900908225528636059[24] = 0;
   out_8900908225528636059[25] = 0;
   out_8900908225528636059[26] = 0;
   out_8900908225528636059[27] = 0;
   out_8900908225528636059[28] = 0;
   out_8900908225528636059[29] = 0;
   out_8900908225528636059[30] = 1;
   out_8900908225528636059[31] = 0;
   out_8900908225528636059[32] = 0;
   out_8900908225528636059[33] = 0;
   out_8900908225528636059[34] = 0;
   out_8900908225528636059[35] = 0;
   out_8900908225528636059[36] = 0;
   out_8900908225528636059[37] = 0;
   out_8900908225528636059[38] = 0;
   out_8900908225528636059[39] = 0;
   out_8900908225528636059[40] = 1;
   out_8900908225528636059[41] = 0;
   out_8900908225528636059[42] = 0;
   out_8900908225528636059[43] = 0;
   out_8900908225528636059[44] = 0;
   out_8900908225528636059[45] = dt*(stiffness_front*(-state[2] - state[3] + state[7])/state[1] + (-stiffness_front - stiffness_rear)*state[5]/state[4] + (-center_to_front*stiffness_front + center_to_rear*stiffness_rear)*state[6]/state[4]);
   out_8900908225528636059[46] = -dt*stiffness_front*(-state[2] - state[3] + state[7])*state[0]/pow(state[1], 2);
   out_8900908225528636059[47] = -dt*stiffness_front*state[0]/state[1];
   out_8900908225528636059[48] = -dt*stiffness_front*state[0]/state[1];
   out_8900908225528636059[49] = dt*(-(-stiffness_front*state[0] - stiffness_rear*state[0])*state[5]/pow(state[4], 2) + (-(-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/pow(state[4], 2) - 1)*state[6]);
   out_8900908225528636059[50] = dt*(-stiffness_front*state[0] - stiffness_rear*state[0])/state[4] + 1;
   out_8900908225528636059[51] = dt*((-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/state[4] - state[4]);
   out_8900908225528636059[52] = dt*stiffness_front*state[0]/state[1];
   out_8900908225528636059[53] = -9.8100000000000005*dt;
   out_8900908225528636059[54] = dt*(center_to_front*stiffness_front*(-state[2] - state[3] + state[7])/(rotational_inertia*state[1]) + (-center_to_front*stiffness_front + center_to_rear*stiffness_rear)*state[5]/(rotational_inertia*state[4]) + (-pow(center_to_front, 2)*stiffness_front - pow(center_to_rear, 2)*stiffness_rear)*state[6]/(rotational_inertia*state[4]));
   out_8900908225528636059[55] = -center_to_front*dt*stiffness_front*(-state[2] - state[3] + state[7])*state[0]/(rotational_inertia*pow(state[1], 2));
   out_8900908225528636059[56] = -center_to_front*dt*stiffness_front*state[0]/(rotational_inertia*state[1]);
   out_8900908225528636059[57] = -center_to_front*dt*stiffness_front*state[0]/(rotational_inertia*state[1]);
   out_8900908225528636059[58] = dt*(-(-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])*state[5]/(rotational_inertia*pow(state[4], 2)) - (-pow(center_to_front, 2)*stiffness_front*state[0] - pow(center_to_rear, 2)*stiffness_rear*state[0])*state[6]/(rotational_inertia*pow(state[4], 2)));
   out_8900908225528636059[59] = dt*(-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/(rotational_inertia*state[4]);
   out_8900908225528636059[60] = dt*(-pow(center_to_front, 2)*stiffness_front*state[0] - pow(center_to_rear, 2)*stiffness_rear*state[0])/(rotational_inertia*state[4]) + 1;
   out_8900908225528636059[61] = center_to_front*dt*stiffness_front*state[0]/(rotational_inertia*state[1]);
   out_8900908225528636059[62] = 0;
   out_8900908225528636059[63] = 0;
   out_8900908225528636059[64] = 0;
   out_8900908225528636059[65] = 0;
   out_8900908225528636059[66] = 0;
   out_8900908225528636059[67] = 0;
   out_8900908225528636059[68] = 0;
   out_8900908225528636059[69] = 0;
   out_8900908225528636059[70] = 1;
   out_8900908225528636059[71] = 0;
   out_8900908225528636059[72] = 0;
   out_8900908225528636059[73] = 0;
   out_8900908225528636059[74] = 0;
   out_8900908225528636059[75] = 0;
   out_8900908225528636059[76] = 0;
   out_8900908225528636059[77] = 0;
   out_8900908225528636059[78] = 0;
   out_8900908225528636059[79] = 0;
   out_8900908225528636059[80] = 1;
}
void h_25(double *state, double *unused, double *out_9053035460746346226) {
   out_9053035460746346226[0] = state[6];
}
void H_25(double *state, double *unused, double *out_2731151853119492568) {
   out_2731151853119492568[0] = 0;
   out_2731151853119492568[1] = 0;
   out_2731151853119492568[2] = 0;
   out_2731151853119492568[3] = 0;
   out_2731151853119492568[4] = 0;
   out_2731151853119492568[5] = 0;
   out_2731151853119492568[6] = 1;
   out_2731151853119492568[7] = 0;
   out_2731151853119492568[8] = 0;
}
void h_24(double *state, double *unused, double *out_7586814325641260618) {
   out_7586814325641260618[0] = state[4];
   out_7586814325641260618[1] = state[5];
}
void H_24(double *state, double *unused, double *out_7477661180086001602) {
   out_7477661180086001602[0] = 0;
   out_7477661180086001602[1] = 0;
   out_7477661180086001602[2] = 0;
   out_7477661180086001602[3] = 0;
   out_7477661180086001602[4] = 1;
   out_7477661180086001602[5] = 0;
   out_7477661180086001602[6] = 0;
   out_7477661180086001602[7] = 0;
   out_7477661180086001602[8] = 0;
   out_7477661180086001602[9] = 0;
   out_7477661180086001602[10] = 0;
   out_7477661180086001602[11] = 0;
   out_7477661180086001602[12] = 0;
   out_7477661180086001602[13] = 0;
   out_7477661180086001602[14] = 1;
   out_7477661180086001602[15] = 0;
   out_7477661180086001602[16] = 0;
   out_7477661180086001602[17] = 0;
}
void h_30(double *state, double *unused, double *out_6445982622607720429) {
   out_6445982622607720429[0] = state[4];
}
void H_30(double *state, double *unused, double *out_4185538488372124187) {
   out_4185538488372124187[0] = 0;
   out_4185538488372124187[1] = 0;
   out_4185538488372124187[2] = 0;
   out_4185538488372124187[3] = 0;
   out_4185538488372124187[4] = 1;
   out_4185538488372124187[5] = 0;
   out_4185538488372124187[6] = 0;
   out_4185538488372124187[7] = 0;
   out_4185538488372124187[8] = 0;
}
void h_26(double *state, double *unused, double *out_6999088183440985542) {
   out_6999088183440985542[0] = state[7];
}
void H_26(double *state, double *unused, double *out_573374116641308033) {
   out_573374116641308033[0] = 0;
   out_573374116641308033[1] = 0;
   out_573374116641308033[2] = 0;
   out_573374116641308033[3] = 0;
   out_573374116641308033[4] = 0;
   out_573374116641308033[5] = 0;
   out_573374116641308033[6] = 0;
   out_573374116641308033[7] = 1;
   out_573374116641308033[8] = 0;
}
void h_27(double *state, double *unused, double *out_5241248580317879358) {
   out_5241248580317879358[0] = state[3];
}
void H_27(double *state, double *unused, double *out_2010775176571699276) {
   out_2010775176571699276[0] = 0;
   out_2010775176571699276[1] = 0;
   out_2010775176571699276[2] = 0;
   out_2010775176571699276[3] = 1;
   out_2010775176571699276[4] = 0;
   out_2010775176571699276[5] = 0;
   out_2010775176571699276[6] = 0;
   out_2010775176571699276[7] = 0;
   out_2010775176571699276[8] = 0;
}
void h_29(double *state, double *unused, double *out_5842666737931242912) {
   out_5842666737931242912[0] = state[1];
}
void H_29(double *state, double *unused, double *out_297412449702148243) {
   out_297412449702148243[0] = 0;
   out_297412449702148243[1] = 1;
   out_297412449702148243[2] = 0;
   out_297412449702148243[3] = 0;
   out_297412449702148243[4] = 0;
   out_297412449702148243[5] = 0;
   out_297412449702148243[6] = 0;
   out_297412449702148243[7] = 0;
   out_297412449702148243[8] = 0;
}
void h_28(double *state, double *unused, double *out_5072739556400351106) {
   out_5072739556400351106[0] = state[0];
}
void H_28(double *state, double *unused, double *out_4784986567367382331) {
   out_4784986567367382331[0] = 1;
   out_4784986567367382331[1] = 0;
   out_4784986567367382331[2] = 0;
   out_4784986567367382331[3] = 0;
   out_4784986567367382331[4] = 0;
   out_4784986567367382331[5] = 0;
   out_4784986567367382331[6] = 0;
   out_4784986567367382331[7] = 0;
   out_4784986567367382331[8] = 0;
}
void h_31(double *state, double *unused, double *out_2622873386612854454) {
   out_2622873386612854454[0] = state[8];
}
void H_31(double *state, double *unused, double *out_4345523397392324685) {
   out_4345523397392324685[0] = 0;
   out_4345523397392324685[1] = 0;
   out_4345523397392324685[2] = 0;
   out_4345523397392324685[3] = 0;
   out_4345523397392324685[4] = 0;
   out_4345523397392324685[5] = 0;
   out_4345523397392324685[6] = 0;
   out_4345523397392324685[7] = 0;
   out_4345523397392324685[8] = 1;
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
void car_err_fun(double *nom_x, double *delta_x, double *out_4759457139366425972) {
  err_fun(nom_x, delta_x, out_4759457139366425972);
}
void car_inv_err_fun(double *nom_x, double *true_x, double *out_23605637820434407) {
  inv_err_fun(nom_x, true_x, out_23605637820434407);
}
void car_H_mod_fun(double *state, double *out_791896785525872580) {
  H_mod_fun(state, out_791896785525872580);
}
void car_f_fun(double *state, double dt, double *out_5432665560025700691) {
  f_fun(state,  dt, out_5432665560025700691);
}
void car_F_fun(double *state, double dt, double *out_8900908225528636059) {
  F_fun(state,  dt, out_8900908225528636059);
}
void car_h_25(double *state, double *unused, double *out_9053035460746346226) {
  h_25(state, unused, out_9053035460746346226);
}
void car_H_25(double *state, double *unused, double *out_2731151853119492568) {
  H_25(state, unused, out_2731151853119492568);
}
void car_h_24(double *state, double *unused, double *out_7586814325641260618) {
  h_24(state, unused, out_7586814325641260618);
}
void car_H_24(double *state, double *unused, double *out_7477661180086001602) {
  H_24(state, unused, out_7477661180086001602);
}
void car_h_30(double *state, double *unused, double *out_6445982622607720429) {
  h_30(state, unused, out_6445982622607720429);
}
void car_H_30(double *state, double *unused, double *out_4185538488372124187) {
  H_30(state, unused, out_4185538488372124187);
}
void car_h_26(double *state, double *unused, double *out_6999088183440985542) {
  h_26(state, unused, out_6999088183440985542);
}
void car_H_26(double *state, double *unused, double *out_573374116641308033) {
  H_26(state, unused, out_573374116641308033);
}
void car_h_27(double *state, double *unused, double *out_5241248580317879358) {
  h_27(state, unused, out_5241248580317879358);
}
void car_H_27(double *state, double *unused, double *out_2010775176571699276) {
  H_27(state, unused, out_2010775176571699276);
}
void car_h_29(double *state, double *unused, double *out_5842666737931242912) {
  h_29(state, unused, out_5842666737931242912);
}
void car_H_29(double *state, double *unused, double *out_297412449702148243) {
  H_29(state, unused, out_297412449702148243);
}
void car_h_28(double *state, double *unused, double *out_5072739556400351106) {
  h_28(state, unused, out_5072739556400351106);
}
void car_H_28(double *state, double *unused, double *out_4784986567367382331) {
  H_28(state, unused, out_4784986567367382331);
}
void car_h_31(double *state, double *unused, double *out_2622873386612854454) {
  h_31(state, unused, out_2622873386612854454);
}
void car_H_31(double *state, double *unused, double *out_4345523397392324685) {
  H_31(state, unused, out_4345523397392324685);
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

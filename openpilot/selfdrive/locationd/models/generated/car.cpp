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
void err_fun(double *nom_x, double *delta_x, double *out_2815929738884322320) {
   out_2815929738884322320[0] = delta_x[0] + nom_x[0];
   out_2815929738884322320[1] = delta_x[1] + nom_x[1];
   out_2815929738884322320[2] = delta_x[2] + nom_x[2];
   out_2815929738884322320[3] = delta_x[3] + nom_x[3];
   out_2815929738884322320[4] = delta_x[4] + nom_x[4];
   out_2815929738884322320[5] = delta_x[5] + nom_x[5];
   out_2815929738884322320[6] = delta_x[6] + nom_x[6];
   out_2815929738884322320[7] = delta_x[7] + nom_x[7];
   out_2815929738884322320[8] = delta_x[8] + nom_x[8];
}
void inv_err_fun(double *nom_x, double *true_x, double *out_205167452856797280) {
   out_205167452856797280[0] = -nom_x[0] + true_x[0];
   out_205167452856797280[1] = -nom_x[1] + true_x[1];
   out_205167452856797280[2] = -nom_x[2] + true_x[2];
   out_205167452856797280[3] = -nom_x[3] + true_x[3];
   out_205167452856797280[4] = -nom_x[4] + true_x[4];
   out_205167452856797280[5] = -nom_x[5] + true_x[5];
   out_205167452856797280[6] = -nom_x[6] + true_x[6];
   out_205167452856797280[7] = -nom_x[7] + true_x[7];
   out_205167452856797280[8] = -nom_x[8] + true_x[8];
}
void H_mod_fun(double *state, double *out_7993801136074170991) {
   out_7993801136074170991[0] = 1.0;
   out_7993801136074170991[1] = 0.0;
   out_7993801136074170991[2] = 0.0;
   out_7993801136074170991[3] = 0.0;
   out_7993801136074170991[4] = 0.0;
   out_7993801136074170991[5] = 0.0;
   out_7993801136074170991[6] = 0.0;
   out_7993801136074170991[7] = 0.0;
   out_7993801136074170991[8] = 0.0;
   out_7993801136074170991[9] = 0.0;
   out_7993801136074170991[10] = 1.0;
   out_7993801136074170991[11] = 0.0;
   out_7993801136074170991[12] = 0.0;
   out_7993801136074170991[13] = 0.0;
   out_7993801136074170991[14] = 0.0;
   out_7993801136074170991[15] = 0.0;
   out_7993801136074170991[16] = 0.0;
   out_7993801136074170991[17] = 0.0;
   out_7993801136074170991[18] = 0.0;
   out_7993801136074170991[19] = 0.0;
   out_7993801136074170991[20] = 1.0;
   out_7993801136074170991[21] = 0.0;
   out_7993801136074170991[22] = 0.0;
   out_7993801136074170991[23] = 0.0;
   out_7993801136074170991[24] = 0.0;
   out_7993801136074170991[25] = 0.0;
   out_7993801136074170991[26] = 0.0;
   out_7993801136074170991[27] = 0.0;
   out_7993801136074170991[28] = 0.0;
   out_7993801136074170991[29] = 0.0;
   out_7993801136074170991[30] = 1.0;
   out_7993801136074170991[31] = 0.0;
   out_7993801136074170991[32] = 0.0;
   out_7993801136074170991[33] = 0.0;
   out_7993801136074170991[34] = 0.0;
   out_7993801136074170991[35] = 0.0;
   out_7993801136074170991[36] = 0.0;
   out_7993801136074170991[37] = 0.0;
   out_7993801136074170991[38] = 0.0;
   out_7993801136074170991[39] = 0.0;
   out_7993801136074170991[40] = 1.0;
   out_7993801136074170991[41] = 0.0;
   out_7993801136074170991[42] = 0.0;
   out_7993801136074170991[43] = 0.0;
   out_7993801136074170991[44] = 0.0;
   out_7993801136074170991[45] = 0.0;
   out_7993801136074170991[46] = 0.0;
   out_7993801136074170991[47] = 0.0;
   out_7993801136074170991[48] = 0.0;
   out_7993801136074170991[49] = 0.0;
   out_7993801136074170991[50] = 1.0;
   out_7993801136074170991[51] = 0.0;
   out_7993801136074170991[52] = 0.0;
   out_7993801136074170991[53] = 0.0;
   out_7993801136074170991[54] = 0.0;
   out_7993801136074170991[55] = 0.0;
   out_7993801136074170991[56] = 0.0;
   out_7993801136074170991[57] = 0.0;
   out_7993801136074170991[58] = 0.0;
   out_7993801136074170991[59] = 0.0;
   out_7993801136074170991[60] = 1.0;
   out_7993801136074170991[61] = 0.0;
   out_7993801136074170991[62] = 0.0;
   out_7993801136074170991[63] = 0.0;
   out_7993801136074170991[64] = 0.0;
   out_7993801136074170991[65] = 0.0;
   out_7993801136074170991[66] = 0.0;
   out_7993801136074170991[67] = 0.0;
   out_7993801136074170991[68] = 0.0;
   out_7993801136074170991[69] = 0.0;
   out_7993801136074170991[70] = 1.0;
   out_7993801136074170991[71] = 0.0;
   out_7993801136074170991[72] = 0.0;
   out_7993801136074170991[73] = 0.0;
   out_7993801136074170991[74] = 0.0;
   out_7993801136074170991[75] = 0.0;
   out_7993801136074170991[76] = 0.0;
   out_7993801136074170991[77] = 0.0;
   out_7993801136074170991[78] = 0.0;
   out_7993801136074170991[79] = 0.0;
   out_7993801136074170991[80] = 1.0;
}
void f_fun(double *state, double dt, double *out_1246785915345283992) {
   out_1246785915345283992[0] = state[0];
   out_1246785915345283992[1] = state[1];
   out_1246785915345283992[2] = state[2];
   out_1246785915345283992[3] = state[3];
   out_1246785915345283992[4] = state[4];
   out_1246785915345283992[5] = dt*(stiffness_front*(-state[2] - state[3] + state[7])*state[0]/state[1] + (-stiffness_front*state[0] - stiffness_rear*state[0])*state[5]/state[4] + ((-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/state[4] - state[4])*state[6] - 9.8100000000000005*state[8]) + state[5];
   out_1246785915345283992[6] = dt*(center_to_front*stiffness_front*(-state[2] - state[3] + state[7])*state[0]/(rotational_inertia*state[1]) + (-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])*state[5]/(rotational_inertia*state[4]) + (-pow(center_to_front, 2)*stiffness_front*state[0] - pow(center_to_rear, 2)*stiffness_rear*state[0])*state[6]/(rotational_inertia*state[4])) + state[6];
   out_1246785915345283992[7] = state[7];
   out_1246785915345283992[8] = state[8];
}
void F_fun(double *state, double dt, double *out_7310061095678782607) {
   out_7310061095678782607[0] = 1;
   out_7310061095678782607[1] = 0;
   out_7310061095678782607[2] = 0;
   out_7310061095678782607[3] = 0;
   out_7310061095678782607[4] = 0;
   out_7310061095678782607[5] = 0;
   out_7310061095678782607[6] = 0;
   out_7310061095678782607[7] = 0;
   out_7310061095678782607[8] = 0;
   out_7310061095678782607[9] = 0;
   out_7310061095678782607[10] = 1;
   out_7310061095678782607[11] = 0;
   out_7310061095678782607[12] = 0;
   out_7310061095678782607[13] = 0;
   out_7310061095678782607[14] = 0;
   out_7310061095678782607[15] = 0;
   out_7310061095678782607[16] = 0;
   out_7310061095678782607[17] = 0;
   out_7310061095678782607[18] = 0;
   out_7310061095678782607[19] = 0;
   out_7310061095678782607[20] = 1;
   out_7310061095678782607[21] = 0;
   out_7310061095678782607[22] = 0;
   out_7310061095678782607[23] = 0;
   out_7310061095678782607[24] = 0;
   out_7310061095678782607[25] = 0;
   out_7310061095678782607[26] = 0;
   out_7310061095678782607[27] = 0;
   out_7310061095678782607[28] = 0;
   out_7310061095678782607[29] = 0;
   out_7310061095678782607[30] = 1;
   out_7310061095678782607[31] = 0;
   out_7310061095678782607[32] = 0;
   out_7310061095678782607[33] = 0;
   out_7310061095678782607[34] = 0;
   out_7310061095678782607[35] = 0;
   out_7310061095678782607[36] = 0;
   out_7310061095678782607[37] = 0;
   out_7310061095678782607[38] = 0;
   out_7310061095678782607[39] = 0;
   out_7310061095678782607[40] = 1;
   out_7310061095678782607[41] = 0;
   out_7310061095678782607[42] = 0;
   out_7310061095678782607[43] = 0;
   out_7310061095678782607[44] = 0;
   out_7310061095678782607[45] = dt*(stiffness_front*(-state[2] - state[3] + state[7])/state[1] + (-stiffness_front - stiffness_rear)*state[5]/state[4] + (-center_to_front*stiffness_front + center_to_rear*stiffness_rear)*state[6]/state[4]);
   out_7310061095678782607[46] = -dt*stiffness_front*(-state[2] - state[3] + state[7])*state[0]/pow(state[1], 2);
   out_7310061095678782607[47] = -dt*stiffness_front*state[0]/state[1];
   out_7310061095678782607[48] = -dt*stiffness_front*state[0]/state[1];
   out_7310061095678782607[49] = dt*(-(-stiffness_front*state[0] - stiffness_rear*state[0])*state[5]/pow(state[4], 2) + (-(-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/pow(state[4], 2) - 1)*state[6]);
   out_7310061095678782607[50] = dt*(-stiffness_front*state[0] - stiffness_rear*state[0])/state[4] + 1;
   out_7310061095678782607[51] = dt*((-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/state[4] - state[4]);
   out_7310061095678782607[52] = dt*stiffness_front*state[0]/state[1];
   out_7310061095678782607[53] = -9.8100000000000005*dt;
   out_7310061095678782607[54] = dt*(center_to_front*stiffness_front*(-state[2] - state[3] + state[7])/(rotational_inertia*state[1]) + (-center_to_front*stiffness_front + center_to_rear*stiffness_rear)*state[5]/(rotational_inertia*state[4]) + (-pow(center_to_front, 2)*stiffness_front - pow(center_to_rear, 2)*stiffness_rear)*state[6]/(rotational_inertia*state[4]));
   out_7310061095678782607[55] = -center_to_front*dt*stiffness_front*(-state[2] - state[3] + state[7])*state[0]/(rotational_inertia*pow(state[1], 2));
   out_7310061095678782607[56] = -center_to_front*dt*stiffness_front*state[0]/(rotational_inertia*state[1]);
   out_7310061095678782607[57] = -center_to_front*dt*stiffness_front*state[0]/(rotational_inertia*state[1]);
   out_7310061095678782607[58] = dt*(-(-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])*state[5]/(rotational_inertia*pow(state[4], 2)) - (-pow(center_to_front, 2)*stiffness_front*state[0] - pow(center_to_rear, 2)*stiffness_rear*state[0])*state[6]/(rotational_inertia*pow(state[4], 2)));
   out_7310061095678782607[59] = dt*(-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/(rotational_inertia*state[4]);
   out_7310061095678782607[60] = dt*(-pow(center_to_front, 2)*stiffness_front*state[0] - pow(center_to_rear, 2)*stiffness_rear*state[0])/(rotational_inertia*state[4]) + 1;
   out_7310061095678782607[61] = center_to_front*dt*stiffness_front*state[0]/(rotational_inertia*state[1]);
   out_7310061095678782607[62] = 0;
   out_7310061095678782607[63] = 0;
   out_7310061095678782607[64] = 0;
   out_7310061095678782607[65] = 0;
   out_7310061095678782607[66] = 0;
   out_7310061095678782607[67] = 0;
   out_7310061095678782607[68] = 0;
   out_7310061095678782607[69] = 0;
   out_7310061095678782607[70] = 1;
   out_7310061095678782607[71] = 0;
   out_7310061095678782607[72] = 0;
   out_7310061095678782607[73] = 0;
   out_7310061095678782607[74] = 0;
   out_7310061095678782607[75] = 0;
   out_7310061095678782607[76] = 0;
   out_7310061095678782607[77] = 0;
   out_7310061095678782607[78] = 0;
   out_7310061095678782607[79] = 0;
   out_7310061095678782607[80] = 1;
}
void h_25(double *state, double *unused, double *out_6589944632254138091) {
   out_6589944632254138091[0] = state[6];
}
void H_25(double *state, double *unused, double *out_6929962287645888948) {
   out_6929962287645888948[0] = 0;
   out_6929962287645888948[1] = 0;
   out_6929962287645888948[2] = 0;
   out_6929962287645888948[3] = 0;
   out_6929962287645888948[4] = 0;
   out_6929962287645888948[5] = 0;
   out_6929962287645888948[6] = 1;
   out_6929962287645888948[7] = 0;
   out_6929962287645888948[8] = 0;
}
void h_24(double *state, double *unused, double *out_5322287187528038651) {
   out_5322287187528038651[0] = state[4];
   out_5322287187528038651[1] = state[5];
}
void H_24(double *state, double *unused, double *out_6770272459097153634) {
   out_6770272459097153634[0] = 0;
   out_6770272459097153634[1] = 0;
   out_6770272459097153634[2] = 0;
   out_6770272459097153634[3] = 0;
   out_6770272459097153634[4] = 1;
   out_6770272459097153634[5] = 0;
   out_6770272459097153634[6] = 0;
   out_6770272459097153634[7] = 0;
   out_6770272459097153634[8] = 0;
   out_6770272459097153634[9] = 0;
   out_6770272459097153634[10] = 0;
   out_6770272459097153634[11] = 0;
   out_6770272459097153634[12] = 0;
   out_6770272459097153634[13] = 0;
   out_6770272459097153634[14] = 1;
   out_6770272459097153634[15] = 0;
   out_6770272459097153634[16] = 0;
   out_6770272459097153634[17] = 0;
}
void h_30(double *state, double *unused, double *out_5689685401484279222) {
   out_5689685401484279222[0] = state[4];
}
void H_30(double *state, double *unused, double *out_13271946154272193) {
   out_13271946154272193[0] = 0;
   out_13271946154272193[1] = 0;
   out_13271946154272193[2] = 0;
   out_13271946154272193[3] = 0;
   out_13271946154272193[4] = 1;
   out_13271946154272193[5] = 0;
   out_13271946154272193[6] = 0;
   out_13271946154272193[7] = 0;
   out_13271946154272193[8] = 0;
}
void h_26(double *state, double *unused, double *out_6358017154811423248) {
   out_6358017154811423248[0] = state[7];
}
void H_26(double *state, double *unused, double *out_7775278467189606444) {
   out_7775278467189606444[0] = 0;
   out_7775278467189606444[1] = 0;
   out_7775278467189606444[2] = 0;
   out_7775278467189606444[3] = 0;
   out_7775278467189606444[4] = 0;
   out_7775278467189606444[5] = 0;
   out_7775278467189606444[6] = 0;
   out_7775278467189606444[7] = 1;
   out_7775278467189606444[8] = 0;
}
void h_27(double *state, double *unused, double *out_72624103313742770) {
   out_72624103313742770[0] = state[3];
}
void H_27(double *state, double *unused, double *out_2188035257954697104) {
   out_2188035257954697104[0] = 0;
   out_2188035257954697104[1] = 0;
   out_2188035257954697104[2] = 0;
   out_2188035257954697104[3] = 1;
   out_2188035257954697104[4] = 0;
   out_2188035257954697104[5] = 0;
   out_2188035257954697104[6] = 0;
   out_2188035257954697104[7] = 0;
   out_2188035257954697104[8] = 0;
}
void h_29(double *state, double *unused, double *out_2273412111835209206) {
   out_2273412111835209206[0] = state[1];
}
void H_29(double *state, double *unused, double *out_496959398160119991) {
   out_496959398160119991[0] = 0;
   out_496959398160119991[1] = 1;
   out_496959398160119991[2] = 0;
   out_496959398160119991[3] = 0;
   out_496959398160119991[4] = 0;
   out_496959398160119991[5] = 0;
   out_496959398160119991[6] = 0;
   out_496959398160119991[7] = 0;
   out_496959398160119991[8] = 0;
}
void h_28(double *state, double *unused, double *out_7876503537109418405) {
   out_7876503537109418405[0] = state[0];
}
void H_28(double *state, double *unused, double *out_4585439618909410583) {
   out_4585439618909410583[0] = 1;
   out_4585439618909410583[1] = 0;
   out_4585439618909410583[2] = 0;
   out_4585439618909410583[3] = 0;
   out_4585439618909410583[4] = 0;
   out_4585439618909410583[5] = 0;
   out_4585439618909410583[6] = 0;
   out_4585439618909410583[7] = 0;
   out_4585439618909410583[8] = 0;
}
void h_31(double *state, double *unused, double *out_373505113011605602) {
   out_373505113011605602[0] = state[8];
}
void H_31(double *state, double *unused, double *out_6899316325768928520) {
   out_6899316325768928520[0] = 0;
   out_6899316325768928520[1] = 0;
   out_6899316325768928520[2] = 0;
   out_6899316325768928520[3] = 0;
   out_6899316325768928520[4] = 0;
   out_6899316325768928520[5] = 0;
   out_6899316325768928520[6] = 0;
   out_6899316325768928520[7] = 0;
   out_6899316325768928520[8] = 1;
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
void car_err_fun(double *nom_x, double *delta_x, double *out_2815929738884322320) {
  err_fun(nom_x, delta_x, out_2815929738884322320);
}
void car_inv_err_fun(double *nom_x, double *true_x, double *out_205167452856797280) {
  inv_err_fun(nom_x, true_x, out_205167452856797280);
}
void car_H_mod_fun(double *state, double *out_7993801136074170991) {
  H_mod_fun(state, out_7993801136074170991);
}
void car_f_fun(double *state, double dt, double *out_1246785915345283992) {
  f_fun(state,  dt, out_1246785915345283992);
}
void car_F_fun(double *state, double dt, double *out_7310061095678782607) {
  F_fun(state,  dt, out_7310061095678782607);
}
void car_h_25(double *state, double *unused, double *out_6589944632254138091) {
  h_25(state, unused, out_6589944632254138091);
}
void car_H_25(double *state, double *unused, double *out_6929962287645888948) {
  H_25(state, unused, out_6929962287645888948);
}
void car_h_24(double *state, double *unused, double *out_5322287187528038651) {
  h_24(state, unused, out_5322287187528038651);
}
void car_H_24(double *state, double *unused, double *out_6770272459097153634) {
  H_24(state, unused, out_6770272459097153634);
}
void car_h_30(double *state, double *unused, double *out_5689685401484279222) {
  h_30(state, unused, out_5689685401484279222);
}
void car_H_30(double *state, double *unused, double *out_13271946154272193) {
  H_30(state, unused, out_13271946154272193);
}
void car_h_26(double *state, double *unused, double *out_6358017154811423248) {
  h_26(state, unused, out_6358017154811423248);
}
void car_H_26(double *state, double *unused, double *out_7775278467189606444) {
  H_26(state, unused, out_7775278467189606444);
}
void car_h_27(double *state, double *unused, double *out_72624103313742770) {
  h_27(state, unused, out_72624103313742770);
}
void car_H_27(double *state, double *unused, double *out_2188035257954697104) {
  H_27(state, unused, out_2188035257954697104);
}
void car_h_29(double *state, double *unused, double *out_2273412111835209206) {
  h_29(state, unused, out_2273412111835209206);
}
void car_H_29(double *state, double *unused, double *out_496959398160119991) {
  H_29(state, unused, out_496959398160119991);
}
void car_h_28(double *state, double *unused, double *out_7876503537109418405) {
  h_28(state, unused, out_7876503537109418405);
}
void car_H_28(double *state, double *unused, double *out_4585439618909410583) {
  H_28(state, unused, out_4585439618909410583);
}
void car_h_31(double *state, double *unused, double *out_373505113011605602) {
  h_31(state, unused, out_373505113011605602);
}
void car_H_31(double *state, double *unused, double *out_6899316325768928520) {
  H_31(state, unused, out_6899316325768928520);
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
